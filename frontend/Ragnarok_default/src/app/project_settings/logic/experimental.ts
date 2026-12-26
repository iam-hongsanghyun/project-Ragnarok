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
        return Array.isArray(rows) && rows.length > 0;
      }),
    );
    const hasOption = Boolean(
      runOptions && entry.options?.some((key) => {
        const opt = runOptions[key];
        return Boolean(opt && typeof opt === 'object' && (opt as { enabled?: boolean }).enabled === true);
      }),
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
