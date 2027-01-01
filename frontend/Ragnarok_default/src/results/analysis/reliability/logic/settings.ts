/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { ConvergenceConfig, CorrelatedSamplingConfig, ElccConfig, OutageMcConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultOutageMcConfig(): OutageMcConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    includeRenewableEnsemble: false,
    physicalRiskUplift: false,
    physicalRiskSessionId: '',
  };
}

export function defaultCorrelatedSamplingConfig(): CorrelatedSamplingConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    loadSensitivity: null,
    renewableSensitivity: null,
    inflowSensitivity: null,
    loadStd: null,
    renewableStd: null,
    inflowStd: null,
  };
}

export function defaultElccConfig(): ElccConfig {
  return {
    enabled: false,
    nMembers: 200,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    carriers: [],
  };
}

export function defaultConvergenceConfig(): ConvergenceConfig {
  return {
    enabled: false,
    targetMetric: 'eue',
    tolerance: 0.05,
    batchSize: 50,
    maxMembers: 2000,
    seed: 42,
    forcedOutageRate: null,
    mttrHours: null,
    maintenanceEnabled: false,
    maintenanceWeeks: null,
    maintenanceCarriers: [],
  };
}

export const runBlocks: readonly RunBlock[] = [
  { key: 'outageMcConfig', label: 'Outage risk', defaults: defaultOutageMcConfig },
  { key: 'correlatedSamplingConfig', label: 'Correlated risk', defaults: defaultCorrelatedSamplingConfig },
  {
    key: 'elccConfig', label: 'ELCC', defaults: defaultElccConfig,
    take: (c) => ({ ...c, carriers: [...(c.carriers ?? [])] }),
  },
  {
    key: 'convergenceConfig', label: 'Convergence', defaults: defaultConvergenceConfig,
    take: (c) => ({ ...c, maintenanceCarriers: [...(c.maintenanceCarriers ?? [])] }),
  },
];
