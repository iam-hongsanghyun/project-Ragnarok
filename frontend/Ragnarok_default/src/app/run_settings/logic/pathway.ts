import { GridRow, PathwayConfig, PathwayPeriodConfig, Primitive, WorkbookModel } from 'app/types';
import { PATHWAY_CONFIG_SHEET, PATHWAY_PERIODS_SHEET } from 'app/workbook/sheetNames';

export function defaultPathwayConfig(): PathwayConfig {
  return {
    planningMode: 'single_period',
    enabled: false,
    snapshotMappingMode: 'explicit_period_column',
    periods: [],
    selectedPeriod: null,
  };
}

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

function primitiveNumber(value: Primitive, fallback: number | null = null): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

/** Objective weight of a period under a social discount rate: sum over its years k of (1 + r)^-(yearsAfterFirst + k). The backend's own rule (run/engine/pathway.py). */
export function discountedWeight(rate: number, yearsAfterFirst: number, years: number): number {
  if (rate === 0) return years;
  const v = 1 / (1 + rate);
  return (v ** yearsAfterFirst * (1 - v ** years)) / (1 - v);
}

export function readPathwayConfigFromModel(model: WorkbookModel): PathwayConfig {
  const configRow = (model[PATHWAY_CONFIG_SHEET] ?? [])[0] ?? {};
  const periods = (model[PATHWAY_PERIODS_SHEET] ?? [])
    .map((row): PathwayPeriodConfig | null => {
      const period = primitiveNumber(row.period as Primitive, null);
      if (period === null) return null;
      return {
        period,
        objectiveWeight: primitiveNumber(row.objectiveWeight as Primitive, 1) ?? 1,
        yearsWeight: primitiveNumber(row.yearsWeight as Primitive, 1) ?? 1,
      };
    })
    .filter((row): row is PathwayPeriodConfig => !!row)
    .sort((left, right) => left.period - right.period);

  const selected = primitiveNumber(configRow.selectedPeriod as Primitive, null);
  const enabled = primitiveBoolean(configRow.enabled as Primitive, periods.length > 0);
  const rate = configRow.socialDiscountRate === '' ? null : primitiveNumber(configRow.socialDiscountRate as Primitive, null);
  return {
    planningMode: enabled ? 'pathway' : 'single_period',
    enabled,
    snapshotMappingMode:
      configRow.snapshotMappingMode === 'repeat_all_snapshots'
        ? 'repeat_all_snapshots'
        : 'explicit_period_column',
    periods,
    selectedPeriod: selected,
    ...(rate !== null ? { socialDiscountRate: rate } : {}),
  };
}

export function writePathwayConfigToModel(
  model: WorkbookModel,
  config: PathwayConfig,
): WorkbookModel {
  const configRows: GridRow[] = [{
    enabled: config.enabled,
    planningMode: config.planningMode,
    snapshotMappingMode: config.snapshotMappingMode,
    selectedPeriod: config.selectedPeriod,
    ...(config.socialDiscountRate !== undefined ? { socialDiscountRate: config.socialDiscountRate } : {}),
  }];
  const periodRows: GridRow[] = config.periods.map((period) => ({
    period: period.period,
    objectiveWeight: period.objectiveWeight,
    yearsWeight: period.yearsWeight,
  }));
  return {
    ...model,
    [PATHWAY_CONFIG_SHEET]: configRows,
    [PATHWAY_PERIODS_SHEET]: periodRows,
  };
}

export function samePathwayConfig(left: PathwayConfig, right: PathwayConfig): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

export function getDefaultSelectedPeriod(config: PathwayConfig): number | null {
  if (!config.periods.length) return null;
  if (config.selectedPeriod !== null && config.periods.some((row) => row.period === config.selectedPeriod)) {
    return config.selectedPeriod;
  }
  return config.periods[0].period;
}
