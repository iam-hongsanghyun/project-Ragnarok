/**
 * The settings of a run, one block per thing that can be solved or added. Each function states its own blocks in its `offers.ts` (`runBlocks`);
 * scenarios, the payload of a run and the live settings go over what is stated. Of a function that is not installed there is no block.
 */
import { allOf } from 'app/register/register';
import { defaultRetirementConfig } from 'app/retirement/logic/config';
import type { ScenarioPreset } from 'app/types';

/** The run window modes are not blocks: they are settled before a run and kept in sheets of their own. */
type Window = 'pathwayConfig' | 'rollingConfig' | 'samplingConfig';
export type RunBlockKey = Exclude<Extract<keyof ScenarioPreset, `${string}Config`>, Window>;
export type RunBlockConfigs = { [K in RunBlockKey]: NonNullable<ScenarioPreset[K]> };

/** One block. Also as settings of a scenario: `key` is its name in the project file and in the options of a run. */
export type RunBlock = {
  [K in RunBlockKey]: {
    key: K;
    /** Its group in the table of scenario differences. */
    label: string;
    defaults: () => RunBlockConfigs[K];
    /** A copy of given settings that shares nothing with them; fields an old project lacks are filled in here. Without it: a flat copy. */
    take?: (given: RunBlockConfigs[K]) => RunBlockConfigs[K];
  };
}[RunBlockKey];

/** A block as the code that goes over all of them sees it. */
interface AnyBlock { key: RunBlockKey; label: string; defaults: () => object; take?: (given: object) => object }

/** Retirement is of `app/`: several parts have it. */
const OWN: readonly RunBlock[] = [{
  key: 'retirementConfig', label: 'Economic retirement', defaults: defaultRetirementConfig,
  take: (c) => ({ ...defaultRetirementConfig(), ...c, rules: (c.rules ?? []).map((r) => ({ ...r, values: [...(r.values ?? [])] })) }),
}];

export const runBlocks = (): readonly AnyBlock[] => [...OWN, ...allOf('runBlocks')] as unknown as AnyBlock[];

/** The blocks out of `given`, copied; what is not stated has the values of its function. */
export function takeBlocks(given: Partial<RunBlockConfigs>): RunBlockConfigs {
  return Object.fromEntries(runBlocks().map(({ key, defaults, take }) => {
    const config: object = given[key] ?? defaults();
    return [key, take ? take(config) : { ...config }];
  })) as unknown as RunBlockConfigs;
}

type Changes = { [K in RunBlockKey as `on${Capitalize<K>}Change`]: (config: RunBlockConfigs[K]) => void };
/** What the sections get for each block: its settings and how they are changed. */
export type RunBlockProps = RunBlockConfigs & Changes;

export const blockChanges = (change: (key: RunBlockKey, config: object) => void): Changes => Object.fromEntries(
  runBlocks().map(({ key }) => [`on${key[0].toUpperCase()}${key.slice(1)}Change`, (config: object) => change(key, config)]),
) as unknown as Changes;

/** The values of a block that nobody has changed. */
export const defaultBlock = <K extends RunBlockKey>(key: K): RunBlockConfigs[K] => takeBlocks({})[key];
