import type {
  CarbonPriceScheduleEntry,
  CustomConstraint,
  GridRow,
  ModelOverride,
  PathwayConfig,
  Primitive,
  RollingHorizonConfig,
  SamplingConfig,
  ScenarioCatalog,
  ScenarioPreset,
  WorkbookModel,
} from 'app/types';
import { SCENARIO_SHEET } from 'app/workbook/sheetNames';
import { takeBlocks, type RunBlockConfigs } from './blocks';
import { defaultPathwayConfig } from './pathway';
import { defaultRollingConfig, normalizeRollingConfig } from './rolling';
import { cloneSamplingConfig, defaultSamplingConfig } from './sampling';

function primitiveBoolean(value: Primitive, fallback: boolean): boolean {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') return value !== 0;
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === '1' || normalized === 'yes') return true;
    if (normalized === 'false' || normalized === '0' || normalized === 'no') return false;
  }
  return fallback;
}

function primitiveNumber<F = number>(value: Primitive, fallback: F | number = 0): number | F {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

function primitiveString(value: Primitive, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function clonePathwayConfig(config: PathwayConfig): PathwayConfig {
  return {
    ...config,
    periods: config.periods.map((row) => ({ ...row })),
  };
}

function cloneRollingConfig(config: RollingHorizonConfig): RollingHorizonConfig {
  return normalizeRollingConfig({ ...config });
}

function cloneConstraints(constraints: CustomConstraint[]): CustomConstraint[] {
  return constraints.map((row) => ({ ...row }));
}

export function defaultOwnerColumn(): string {
  return 'owner';
}

function cloneSchedule(schedule: CarbonPriceScheduleEntry[]): CarbonPriceScheduleEntry[] {
  return (schedule ?? []).map((row) => ({ ...row }));
}

function cloneModelOverrides(overrides: ModelOverride[] | undefined): ModelOverride[] {
  return (overrides ?? [])
    .filter((o): o is ModelOverride => !!o && !!o.sheet && !!o.name && !!o.column)
    .map((o) => ({ sheet: o.sheet, name: o.name, column: o.column, value: o.value }));
}

export function createScenarioId(): string {
  return `scenario-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function buildScenarioPreset(input: {
  id?: string;
  label?: string;
  notes?: string;
  snapshotStart: number;
  snapshotEnd: number | null;
  snapshotWeight: number;
  carbonPrice: number | null;
  carbonPriceSchedule?: CarbonPriceScheduleEntry[];
  discountRate: number | null;
  forceLp: boolean;
  enableLoadShedding: boolean | null;
  loadSheddingCost: number | null;
  pathwayConfig: PathwayConfig;
  rollingConfig: RollingHorizonConfig;
  ownerColumn?: string;
  samplingConfig?: SamplingConfig;
  constraints: CustomConstraint[];
  modelOverrides?: ModelOverride[];
  // A mode that is not stated (saved before it existed) has the values of its function.
} & Partial<RunBlockConfigs>): ScenarioPreset {
  return {
    id: input.id ?? createScenarioId(),
    label: input.label?.trim() || 'Scenario',
    notes: input.notes ?? '',
    snapshotStart: input.snapshotStart,
    snapshotEnd: input.snapshotEnd,
    snapshotWeight: input.snapshotWeight,
    carbonPrice: input.carbonPrice,
    carbonPriceSchedule: cloneSchedule(input.carbonPriceSchedule ?? []),
    discountRate: input.discountRate,
    forceLp: input.forceLp,
    enableLoadShedding: input.enableLoadShedding,
    loadSheddingCost: input.loadSheddingCost,
    pathwayConfig: clonePathwayConfig(input.pathwayConfig),
    rollingConfig: cloneRollingConfig(input.rollingConfig),
    ...takeBlocks(input),
    ownerColumn: (input.ownerColumn ?? defaultOwnerColumn()) || defaultOwnerColumn(),
    samplingConfig: cloneSamplingConfig(input.samplingConfig ?? defaultSamplingConfig()),
    constraints: cloneConstraints(input.constraints),
    modelOverrides: cloneModelOverrides(input.modelOverrides),
  };
}

export function defaultScenarioCatalog(
  base: Omit<ScenarioPreset, 'id' | 'label' | 'notes' | 'modelOverrides'> & { modelOverrides?: ModelOverride[] },
): ScenarioCatalog {
  const scenario = buildScenarioPreset({
    ...base,
    id: 'scenario-base',
    label: 'Base case',
    notes: '',
  });
  return {
    activeScenarioId: scenario.id,
    scenarios: [scenario],
  };
}

function normalizeScenarioCatalog(catalog: ScenarioCatalog): ScenarioCatalog {
  if (catalog.scenarios.length === 0) {
    return { activeScenarioId: null, scenarios: [] };
  }
  const activeExists = catalog.activeScenarioId !== null
    && catalog.scenarios.some((scenario) => scenario.id === catalog.activeScenarioId);
  return {
    activeScenarioId: activeExists ? catalog.activeScenarioId : catalog.scenarios[0].id,
    scenarios: catalog.scenarios.map((scenario) => ({
      ...scenario,
      label: scenario.label.trim() || 'Scenario',
      notes: scenario.notes ?? '',
      carbonPriceSchedule: cloneSchedule(scenario.carbonPriceSchedule ?? []),
      pathwayConfig: clonePathwayConfig(scenario.pathwayConfig ?? defaultPathwayConfig()),
      rollingConfig: cloneRollingConfig(scenario.rollingConfig ?? defaultRollingConfig()),
      ...takeBlocks(scenario),
      ownerColumn: (scenario.ownerColumn ?? defaultOwnerColumn()) || defaultOwnerColumn(),
      samplingConfig: cloneSamplingConfig(scenario.samplingConfig ?? defaultSamplingConfig()),
      constraints: cloneConstraints(scenario.constraints ?? []),
      modelOverrides: cloneModelOverrides(scenario.modelOverrides),
    })),
  };
}

export function readScenarioCatalogFromModel(model: WorkbookModel): ScenarioCatalog {
  const rows = model[SCENARIO_SHEET] ?? [];
  // A scenario without the end of its window runs to the last snapshot of the model (null: sheets read without their model).
  const snapshotCount = model.snapshots?.length || null;
  const scenarios = rows.map((row): ScenarioPreset | null => {
    const id = primitiveString(row.id as Primitive).trim();
    if (!id) return null;
    try {
      const payload = typeof row.json === 'string' && row.json.trim()
        ? JSON.parse(row.json)
        : {};
      return buildScenarioPreset({
        id,
        label: primitiveString(row.label as Primitive, payload.label ?? 'Scenario'),
        notes: primitiveString(row.notes as Primitive, payload.notes ?? ''),
        snapshotStart: primitiveNumber(payload.snapshotStart as Primitive, 0),
        snapshotEnd: primitiveNumber(payload.snapshotEnd as Primitive, snapshotCount),
        snapshotWeight: primitiveNumber(payload.snapshotWeight as Primitive, 1),
        carbonPrice: payload.carbonPrice === null ? null : primitiveNumber(payload.carbonPrice as Primitive, 0),
        carbonPriceSchedule: Array.isArray(payload.carbonPriceSchedule) ? payload.carbonPriceSchedule : [],
        discountRate: payload.discountRate === null ? null : primitiveNumber(payload.discountRate as Primitive, 0),
        forceLp: primitiveBoolean(payload.forceLp as Primitive, false),
        // Not stated: null, and the run takes the setting of the project (buildRunPayload).
        enableLoadShedding: payload.enableLoadShedding == null ? null : primitiveBoolean(payload.enableLoadShedding as Primitive, false),
        loadSheddingCost: primitiveNumber(payload.loadSheddingCost as Primitive, null),
        pathwayConfig: payload.pathwayConfig ?? defaultPathwayConfig(),
        rollingConfig: payload.rollingConfig ?? defaultRollingConfig(),
        ...takeBlocks(payload),
        ownerColumn: payload.ownerColumn ?? payload.merchantConfig?.ownerColumn ?? defaultOwnerColumn(),
        samplingConfig: payload.samplingConfig ?? defaultSamplingConfig(),
        constraints: Array.isArray(payload.constraints) ? payload.constraints : [],
        modelOverrides: Array.isArray(payload.modelOverrides) ? payload.modelOverrides : [],
      });
    } catch {
      return null;
    }
  }).filter((row): row is ScenarioPreset => !!row);

  const activeScenarioId =
    rows.find((row) => primitiveBoolean(row.active as Primitive, false))?.id as string | undefined;

  return normalizeScenarioCatalog({
    activeScenarioId: activeScenarioId ?? null,
    scenarios,
  });
}

export function writeScenarioCatalogToModel(
  model: WorkbookModel,
  catalog: ScenarioCatalog,
): WorkbookModel {
  const normalized = normalizeScenarioCatalog(catalog);
  const rows: GridRow[] = normalized.scenarios.map(({ id, label, notes, ...settings }) => ({
    id, label, active: id === normalized.activeScenarioId, notes, json: JSON.stringify(settings),
  }));
  return {
    ...model,
    [SCENARIO_SHEET]: rows,
  };
}

export function sameScenarioCatalog(left: ScenarioCatalog, right: ScenarioCatalog): boolean {
  return JSON.stringify(normalizeScenarioCatalog(left)) === JSON.stringify(normalizeScenarioCatalog(right));
}
