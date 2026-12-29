/**
 * The advanced `n.optimize` options (PyPSA 1.4) as the settings of the app hold them. Every key is optional.
 * Their defaults, and how they become run options: `run/queue/options/logic/advancedSolve.ts`.
 */
export type PiecewiseMethod = 'auto' | 'lp' | 'incremental' | 'sos2';

export interface PiecewiseOption {
  component: string;
  attribute: string;
  method: PiecewiseMethod;
  /** Limit the override to these component names. */
  name?: string[];
  /** Constraint sense; omitted = PyPSA default (>= for costs, = for efficiency/rate). */
  sign?: '>=' | '<=' | '=';
}

/** CVaR weights in stochastic mode (`options.riskPreference`): alpha and omega are both fractions in (0,1) / [0,1]. */
export interface RiskPreferenceOptions {
  /** Null = not stated; a run with the preference on asks for both. */
  alpha: number | null;
  omega: number | null;
}

/** Discrete link module size for iterative expansion; one row of `linkUnitSize` / `linkThreshold`. */
export interface LinkUnitOption {
  link: string;
  /** MW per unit. */
  unitSize: number;
  /** Fraction of one unit (0-1) above which a fractional unit rounds up; blank = PyPSA default. */
  threshold?: number;
}

/** Iterative transmission expansion (`options.iterativeExpansion`). Units: see the run-options reference. */
export interface IterativeExpansionOptions {
  enabled: boolean;
  msqThreshold: number;
  minIterations: number;
  maxIterations: number;
  /** MVA per discrete line unit; undefined = continuous expansion. */
  lineUnitSize?: number;
  /** Fraction of a unit (0-1). */
  lineThreshold?: number;
  fractionalLastUnitSize: boolean;
  links: LinkUnitOption[];
}

export type CofiringUnit = 'energy' | 'vol';
export type CofiringScope = 'hourly' | 'period';

/** One blend-share limit block; shares are fractions (0.3 = 30 %), null = no limit on that side. */
export interface CofiringLimits {
  minShare: number | null;
  maxShare: number | null;
  unit: CofiringUnit;
  scope: CofiringScope;
}

/** Gas + H2 co-firing blend-share limits (`options.cofiringConfig`). Undefined in settings = the plants' stored limits apply. */
export interface CofiringOptions extends CofiringLimits {
  enabled: boolean;
  /** Plant ids to constrain; empty = every fuel-network co-firing plant. */
  plants: string[];
  perPlant: Record<string, CofiringLimits>;
}

/** HiGHS crossover after an interior-point solve (`run_crossover`: auto = `choose`). */
export type CrossoverMode = 'on' | 'off' | 'auto';

export interface AdvancedSolveOptions {
  solverName?: string;
  /** Undefined = on. */
  crossover?: CrossoverMode;
  /** Limits of fixed capacity go to HiGHS as variable bounds (less solver memory); undefined = off. */
  fixedLimitsAsBounds?: boolean;
  transmissionLosses?: boolean;
  linearizedUnitCommitment?: boolean;
  committableBigM?: number;
  cycleBasisMethod?: 'bfs-refined' | 'paton';
  computeInfeasibilities?: boolean;
  /** The LOLE / EENS readout every run makes; undefined = on. */
  adequacyReadout?: boolean;
  /** Flexible demand uses none of its flexibility: the system to compare with. */
  flexDemandFixed?: boolean;
  piecewiseOptions?: PiecewiseOption[];
  /** CVaR in stochastic mode; undefined = risk-neutral. */
  riskPreference?: RiskPreferenceOptions;
  /** Size capacities on the LP relaxation, fix them, re-solve the dispatch. */
  twoStage?: boolean;
  iterativeExpansion?: IterativeExpansionOptions;
  cofiringConfig?: CofiringOptions;
}
