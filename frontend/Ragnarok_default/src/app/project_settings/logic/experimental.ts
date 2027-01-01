/**
 * Live registry of experimental (unconfirmed) functions.
 *
 * The backend owns the single source of truth (`backend/data/config/experimental.json`)
 * and serves it in `GET /api/config` (`bundle.experimental`). `ConfigBootstrap` calls
 * `applyExperimentalConfig` once at boot. The default fallback mirrors that file so
 * unit tests that mount UI components without booting `/api/config` see the same list.
 */

export interface ExperimentalEntry {
  id: string;
  function: string;
  items: string[];
  label: string;
  reason: string;
  sheets?: string[];
  options?: string[];
  studies?: string[];
  routes?: string[];
  mcp_tools?: string[];
}

export interface ConfirmedEntry {
  id: string;
  label?: string;
  by?: string;
  date?: string;
  project?: string;
  note?: string;
}

export interface ExperimentalConfig {
  version?: number;
  description?: string;
  entries: ExperimentalEntry[];
  confirmed?: ConfirmedEntry[];
}

const DEFAULT_EXPERIMENTAL_CONFIG: ExperimentalConfig = {
  version: 1,
  entries: [
    {
      id: 'actor-market-stages',
      function: 'structure/stages',
      items: ['MarketSim'],
      label: 'Actor market',
      reason: 'Multi-stage actor market simulation (clock, dispatch, game, baseline, price outlook) is not yet user-confirmed.',
      sheets: [
        'RAGNAROK_SimActors', 'RAGNAROK_SimProjects', 'RAGNAROK_SimSites',
        'RAGNAROK_SimDemands', 'RAGNAROK_SimShapes', 'RAGNAROK_SimOutlooks',
        'RAGNAROK_SimOutlookValues', 'RAGNAROK_SimOutlookDays', 'RAGNAROK_SimMustRun',
        'RAGNAROK_SimDemandPath', 'RAGNAROK_SimBaseline', 'RAGNAROK_SimBaselinePeriods',
        'RAGNAROK_SimMoves',
      ],
    },
    {
      id: 'actor-market-rules',
      function: 'market/rules',
      items: ['actorRules'],
      label: 'Rules of the actor market',
      reason: 'Actor market clearing and settlement rules are not yet user-confirmed.',
      sheets: ['RAGNAROK_SimMarket'],
    },
    {
      id: 'actor-market-companies',
      function: 'market/companies',
      items: ['actorCompanies'],
      label: 'Companies of the actor market',
      reason: 'Actor market company decision rules, project finance, build limits, and ledger are not yet user-confirmed.',
      sheets: [
        'RAGNAROK_SimRules', 'RAGNAROK_SimRuleValues', 'RAGNAROK_SimRuleDocuments',
        'RAGNAROK_SimFinance', 'RAGNAROK_SimBuildLimits',
      ],
    },
    {
      id: 'actor-market-contracts',
      function: 'market/contracts',
      items: ['actorContracts'],
      label: 'Contracts of the actor market',
      reason: 'Actor market PPAs, tariffs, grid finance, and refunds are not yet user-confirmed.',
      sheets: [
        'RAGNAROK_SimContracts', 'RAGNAROK_SimTariffs', 'RAGNAROK_SimPpaOffers',
        'RAGNAROK_SimObligations', 'RAGNAROK_SimCertificates', 'RAGNAROK_SimLines',
        'RAGNAROK_SimLinePlan', 'RAGNAROK_SimGridFinance', 'RAGNAROK_SimGridAssets',
        'RAGNAROK_SimDebtLimits', 'RAGNAROK_SimTariffRules', 'RAGNAROK_SimTariffGroups',
        'RAGNAROK_SimRefunds',
      ],
    },
    {
      id: 'actor-market-policies',
      function: 'policy/support',
      items: ['actorPolicies'],
      label: 'Policies of the actor market',
      reason: 'Actor market policy sets, rules, pairs, and yearly limits are not yet user-confirmed.',
      sheets: [
        'RAGNAROK_SimPolicies', 'RAGNAROK_SimPolicyRules',
        'RAGNAROK_SimPolicyPairs', 'RAGNAROK_SimPolicyLimits',
      ],
    },
    {
      id: 'market-sim-engine',
      function: 'market/rules',
      items: ['marketsim'],
      label: 'Market simulation (merit order / auction)',
      reason: 'Non-PyPSA custom merit-order stack and day-ahead auction engine is not yet user-confirmed.',
      sheets: [
        'RAGNAROK_AuctionOffers', 'RAGNAROK_AuctionBlocks',
        'RAGNAROK_AuctionLimits', 'RAGNAROK_AuctionReserves',
      ],
      options: ['marketSimConfig'],
      studies: ['market-simulation'],
    },
    {
      id: 'chain-stages',
      function: 'structure/stages',
      items: ['Chain'],
      label: 'Stage chain (LT → PASA → MT/SDDP → ST)',
      reason: 'Multi-stage chain orchestration, SDDP water cuts, and rolling plan-following are not yet user-confirmed.',
      sheets: [
        'RAGNAROK_ChainPaths', 'RAGNAROK_WaterCuts',
        'RAGNAROK_InflowScenarios', 'RAGNAROK_InflowSeries', 'RAGNAROK_OutageSamples',
      ],
      options: ['chainRun', 'chainStage', 'chainSettings'],
      studies: ['chain-mt-plan', 'chain-lt-capacities', 'chain-follow', 'chain-updates', 'chain-hand-over'],
    },
    {
      id: 'physical-risk',
      function: 'analysis/climate_risk',
      items: ['PhysicalRisk'],
      label: 'Physical risk',
      reason: 'External climate-risk worker integration (CLIMADA) is not yet user-confirmed.',
    },
    {
      id: 'bidding-analysis',
      function: 'analysis/bidding',
      items: ['bidding'],
      label: 'Bid strategy (market power)',
      reason: 'Strategic mark-up and optimal bid analysis is not yet user-confirmed.',
      options: ['bidStrategyConfig'],
      studies: ['bid-strategy', 'optimal-bid'],
    },
    {
      id: 'reliability-analysis',
      function: 'analysis/reliability',
      items: ['outageMc', 'correlatedSampling', 'elcc', 'convergence'],
      label: 'Reliability studies (Outage MC, ELCC, sampling)',
      reason: 'Monte Carlo outage sampling, correlated sampling, ELCC capacity credit, and convergence studies are not yet user-confirmed.',
      options: ['outageMcConfig', 'correlatedSamplingConfig', 'elccConfig', 'convergenceConfig'],
      studies: ['outage-mc', 'correlated-sampling', 'elcc', 'convergence'],
    },
    {
      id: 'company-asset-swap',
      function: 'analysis/company',
      items: ['assetSwap'],
      label: 'Asset swap (repowering)',
      reason: 'Asset swap / repowering study is not yet user-confirmed.',
      options: ['assetSwapConfig'],
      studies: ['asset-swap'],
    },
    {
      id: 'company-ess',
      function: 'analysis/company',
      items: ['ess'],
      label: 'ESS business case',
      reason: 'Energy-storage business case study is not yet user-confirmed.',
      options: ['essConfig'],
      studies: ['ess'],
    },
    {
      id: 'contracts-procurement',
      function: 'analysis/contracts',
      items: ['procurement'],
      label: 'Procurement strategy',
      reason: 'CVaR-constrained power procurement hedging optimisation is not yet user-confirmed.',
    },
    {
      id: 'run-flow',
      function: 'run/flow',
      items: ['Flow'],
      label: 'Flow (graphical scenario tree)',
      reason: 'Graphical project process, layered scenario tree, and yearly feedback loops are not yet user-confirmed.',
    },
    {
      id: 'component-composites',
      function: 'model/composites',
      items: ['Composites'],
      label: 'Composite plants',
      reason: 'Building plants from composites, templates and conversions is not yet user-confirmed.',
      sheets: ['RAGNAROK_Composites', 'RAGNAROK_CompositeTemplates', 'RAGNAROK_PLANTS'],
    },
    {
      id: 'generation-plants',
      function: 'generation/plants',
      items: ['generation/plants/composites', 'ramp', 'cofiring'],
      label: 'Power plants (CCGT, OCGT, ramp limits, co-firing)',
      reason: 'Building power plants as units, default ramp limits and gas + H2 co-firing is not yet user-confirmed.',
      sheets: ['RAGNAROK_StartCosts'],
      options: ['rampConfig', 'cofiringConfig'],
      studies: ['ramp'],
    },
    {
      id: 'generation-outages',
      function: 'generation/outages',
      items: ['generationOutages', 'relaxMaintenance'],
      label: 'Outages and maintenance',
      reason: 'Outage rates, maintenance placing and dates, and partial outages are not yet user-confirmed.',
      sheets: ['RAGNAROK_MaintenanceRules', 'RAGNAROK_MaintenanceSchedule'],
      studies: ['maintenance'],
    },
    {
      id: 'generation-retirement',
      function: 'generation/retirement',
      items: ['retirement'],
      label: 'Economic retirement',
      reason: 'Economic retirement of units is not yet user-confirmed.',
      options: ['retirementConfig'],
      studies: ['retirement'],
    },
    {
      id: 'generation-expansion',
      function: 'generation/expansion',
      items: ['generationExpansion'],
      label: 'Expansion of power plants',
      reason: 'Expansion room and growth limits are not yet user-confirmed.',
    },
    {
      id: 'renewables-siting',
      function: 'renewables/siting',
      items: ['Siting', 'forge:renewable'],
      label: 'Siting and screening of renewables',
      reason: 'Siting potentials, site screening and weather profiles are not yet user-confirmed.',
      sheets: ['RAGNAROK_SitingPotential'],
    },
    {
      id: 'renewables-outages',
      function: 'renewables/outages',
      items: ['renewablesOutages'],
      label: 'Maintenance of wind and solar',
      reason: 'Maintenance of wind and solar plants is not yet user-confirmed.',
    },
    {
      id: 'renewables-retirement',
      function: 'renewables/retirement',
      items: ['retirement'],
      label: 'Economic retirement of wind and solar',
      reason: 'Economic retirement of wind and solar is not yet user-confirmed.',
    },
    {
      id: 'renewables-expansion',
      function: 'renewables/expansion',
      items: ['renewablesExpansion'],
      label: 'Expansion of wind and solar',
      reason: 'Expansion of wind and solar is not yet user-confirmed.',
    },
    {
      id: 'storage-plants',
      function: 'storage/plants',
      items: ['storage/plants/composites', 'forge:hydroInflow'],
      label: 'Storage plants and hydro inflow',
      reason: 'Building batteries and hydro cascades as units, and inflow of reservoirs is not yet user-confirmed.',
    },
    {
      id: 'storage-outages',
      function: 'storage/outages',
      items: ['storageOutages'],
      label: 'Outages and maintenance of storage',
      reason: 'Outages and maintenance of storage are not yet user-confirmed.',
    },
    {
      id: 'storage-retirement',
      function: 'storage/retirement',
      items: ['retirement'],
      label: 'Economic retirement of storage',
      reason: 'Economic retirement of storage is not yet user-confirmed.',
    },
    {
      id: 'storage-expansion',
      function: 'storage/expansion',
      items: ['storageExpansion'],
      label: 'Expansion of storage',
      reason: 'Expansion of storage is not yet user-confirmed.',
    },
    {
      id: 'demand-p2x',
      function: 'demand/p2x',
      items: ['demand/p2x/composites'],
      label: 'Power-to-X',
      reason: 'Power-to-X chains, their results and the RFNBO rules are not yet user-confirmed.',
      sheets: ['RAGNAROK_P2X'],
      options: ['rfnboConfig'],
    },
    {
      id: 'demand-ev',
      function: 'demand/ev',
      items: ['evFleets', 'forge:evDemand'],
      label: 'EV fleets',
      reason: 'EV fleets, their charging and vehicle-to-grid are not yet user-confirmed.',
      studies: ['ev-fleet'],
    },
    {
      id: 'demand-flexible',
      function: 'demand/flexible',
      items: ['demandResponse', 'flexibilityValue'],
      label: 'Flexible demand',
      reason: 'Demand response, flexible demand resources and the value of flexibility are not yet user-confirmed.',
      sheets: ['RAGNAROK_FlexDemand', 'RAGNAROK_FlexDemandMin', 'RAGNAROK_FlexDemandMax'],
      options: ['demandResponseConfig', 'flexDemandFixed'],
      studies: ['demand-response', 'flex-demand'],
    },
    {
      id: 'demand-forecast',
      function: 'demand/forecast',
      items: ['forge:forecast', 'forge:driverForecast'],
      label: 'Demand forecast',
      reason: 'The demand forecast by growth or by drivers is not yet user-confirmed.',
    },
    {
      id: 'network-reduction',
      function: 'network/reduction',
      items: ['forge:cluster', 'forge:sliceNetwork'],
      label: 'Network reduction',
      reason: 'Clustering and slicing of the network is not yet user-confirmed.',
    },
    {
      id: 'network-line-rating',
      function: 'network/line_rating',
      items: ['forge:seasonalRating'],
      label: 'Seasonal line rating',
      reason: 'Rating of lines by season is not yet user-confirmed.',
    },
    {
      id: 'network-security',
      function: 'network/security',
      items: ['sclopf', 'powerflow', 'contingency'],
      label: 'Network security (SCLOPF, power flow, N-1)',
      reason: 'Security-constrained dispatch, power flow, N-1 contingency and phase shifters are not yet user-confirmed.',
      options: ['securityConstrainedConfig', 'powerFlowConfig', 'contingencyConfig'],
      studies: ['security-constrained', 'power-flow', 'contingency', 'phase-shifters'],
    },
    {
      id: 'network-outages',
      function: 'network/outages',
      items: ['networkOutages'],
      label: 'Outages of the network',
      reason: 'Outages of lines, transformers and links are not yet user-confirmed.',
    },
    {
      id: 'network-expansion',
      function: 'network/expansion',
      items: ['iterativeExpansion', 'networkExpansion'],
      label: 'Expansion of the network',
      reason: 'Expansion of the network and its iterative solve is not yet user-confirmed.',
      options: ['iterativeExpansion'],
    },
    {
      id: 'market-fuel',
      function: 'market/fuel',
      items: ['fuelContracts'],
      label: 'Fuel costs and fuel contracts',
      reason: 'Fuel prices, variable O&M and fuel contracts are not yet user-confirmed.',
      sheets: ['RAGNAROK_FuelPrices', 'RAGNAROK_FuelPriceScenarios', 'RAGNAROK_VariableOM', 'RAGNAROK_FuelContracts'],
      options: ['fuelCosts'],
      studies: ['fuel-costs', 'fuel-contracts'],
    },
    {
      id: 'market-capacity',
      function: 'market/capacity',
      items: ['capacityMarket'],
      label: 'Capacity market',
      reason: 'The capacity market is not yet user-confirmed.',
      options: ['capacityMarketConfig'],
      studies: ['capacity-market'],
    },
    {
      id: 'structure-day-ahead',
      function: 'structure/day_ahead',
      items: ['dayAhead'],
      label: 'Day-ahead and real time',
      reason: 'The day-ahead plan against real time is not yet user-confirmed.',
      sheets: ['RAGNAROK_ForecastLoad', 'RAGNAROK_ForecastAvailability'],
      options: ['dayAheadConfig'],
      studies: ['day-ahead'],
    },
    {
      id: 'structure-horizon',
      function: 'structure/horizon',
      items: ['window', 'planning', 'rolling', 'stochastic', 'riskTwoStage', 'mga'],
      label: 'Horizon (window, pathway, rolling, stochastic, MGA)',
      reason: 'The horizon functions (window, multi-year planning, rolling, sampling, stochastic, risk, two-stage, near-optimal) are not yet user-confirmed.',
      sheets: ['RAGNAROK_Pathway', 'RAGNAROK_Rolling', 'RAGNAROK_Sampling'],
      options: ['pathwayConfig', 'rollingConfig', 'samplingConfig', 'stochasticConfig', 'riskPreference', 'twoStage', 'mgaConfig'],
      studies: ['pathway', 'rolling', 'stochastic', 'near-optimal'],
    },
    {
      id: 'policy-pollutants',
      function: 'policy/carbon',
      items: ['pollutants'],
      label: 'Pollutants (SOx, NOx, dust)',
      reason: 'Pollutant prices, limits, abatement and the emissions breakdown are not yet user-confirmed.',
      sheets: ['RAGNAROK_Pollutants', 'RAGNAROK_EmissionFactors', 'RAGNAROK_Abatement'],
      studies: ['pollutants', 'emissions-breakdown'],
    },
    {
      id: 'policy-control-switches',
      function: 'policy/constraints',
      items: ['ControlPanel'],
      label: 'Control switches',
      reason: 'The control panel and its switches are not yet user-confirmed.',
      options: ['controlSwitches'],
    },
  ],
  confirmed: [],
};

let activeConfig: ExperimentalConfig = DEFAULT_EXPERIMENTAL_CONFIG;

/** Replace the live registry from `GET /api/config`. */
export function applyExperimentalConfig(config: ExperimentalConfig | undefined | null): void {
  if (config && Array.isArray(config.entries)) {
    activeConfig = config;
  }
}

/** Reset to the shipped default registry (mainly for tests). */
export function resetExperimentalConfig(): void {
  activeConfig = DEFAULT_EXPERIMENTAL_CONFIG;
}

export function getExperimentalEntries(): readonly ExperimentalEntry[] {
  return activeConfig.entries;
}

/** Find the experimental entry covering `(fnId, itemId)`, if any. */
export function experimentalEntryForItem(fnId: string, itemId: string): ExperimentalEntry | undefined {
  return activeConfig.entries.find((e) => e.function === fnId && e.items.includes(itemId));
}

/** True when the given item of a function is marked experimental. */
export function isExperimentalItem(fnId: string, itemId: string): boolean {
  return experimentalEntryForItem(fnId, itemId) !== undefined;
}

/** True when every item of a function is marked experimental (so the whole menu entry is experimental). */
export function isExperimentalFunction(fnId: string, itemIds: readonly string[]): boolean {
  return itemIds.length > 0 && itemIds.every((id) => isExperimentalItem(fnId, id));
}

/** A row that says nothing: it is blank, or says `enabled: false` (the app keeps the sheets of the horizon settings also while they are off).
 *  The same rule as `_row_acts` in `backend/experimental.py`, which refuses a run for the other rows. */
function isIdleRow(row: unknown): boolean {
  if (!row || typeof row !== 'object' || Object.values(row).every((v) => v == null || String(v).trim() === '')) return true;
  if (!('enabled' in row)) return false;
  const { enabled } = row as { enabled: unknown };
  return !enabled || ['false', '0', 'no'].includes(String(enabled).trim().toLowerCase());
}

/** Whether a run option is on; the same rule as `option_is_on` in `backend/experimental.py`. */
function optionIsOn(key: string, value: unknown): boolean {
  if (!value || typeof value !== 'object') return Boolean(value);
  const block = value as { enabled?: unknown; parts?: Record<string, { enabled?: unknown } | null> };
  if (block.enabled === true) return true;
  if (block.parts && typeof block.parts === 'object' && Object.values(block.parts).some((p) => p?.enabled === true)) return true;
  // A block without a switch of its own (`chainStage`, `riskPreference`) is on when it states anything.
  return !('enabled' in block) && !key.endsWith('Config') && Object.keys(block).length > 0;
}

/**
 * Experimental entries already used by the open project: non-empty experimental
 * sheets in `model`, enabled experimental run options, or an open experimental tab.
 */
export function experimentalEntriesUsedByProject(
  model: Record<string, unknown> | null | undefined,
  runOptions: Record<string, unknown> | null | undefined,
  openTab?: string,
): ExperimentalEntry[] {
  const used: ExperimentalEntry[] = [];
  for (const entry of activeConfig.entries) {
    const hasSheet = Boolean(
      model && entry.sheets?.some((sheet) => {
        const rows = model[sheet];
        return Array.isArray(rows) && rows.some((row) => !isIdleRow(row));
      }),
    );
    const hasOption = Boolean(
      runOptions && entry.options?.some((key) => optionIsOn(key, runOptions[key])),
    );
    const onTab = Boolean(
      openTab && (entry.items.includes(openTab) || entry.function === openTab),
    );
    if (hasSheet || hasOption || onTab) {
      used.push(entry);
    }
  }
  return used;
}
