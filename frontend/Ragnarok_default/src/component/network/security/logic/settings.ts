/** The settings this function has in a run: scenarios, the next run and the screen hold them (app/run_settings/logic/blocks.ts). */
import type { ContingencyConfig, PowerFlowConfig, SecurityConstrainedConfig } from 'app/types';
import type { RunBlock } from 'app/run_settings/logic/blocks';

export function defaultSclopfConfig(): SecurityConstrainedConfig {
  return { enabled: false };
}

export function defaultPowerFlowConfig(): PowerFlowConfig {
  return { enabled: false, linear: false };
}

export function defaultContingencyConfig(): ContingencyConfig {
  return { enabled: false };
}

export const runBlocks: readonly RunBlock[] = [
  { key: 'securityConstrainedConfig', label: 'Security', defaults: defaultSclopfConfig },
  { key: 'powerFlowConfig', label: 'Power flow', defaults: defaultPowerFlowConfig },
  { key: 'contingencyConfig', label: 'Contingency', defaults: defaultContingencyConfig },
];
