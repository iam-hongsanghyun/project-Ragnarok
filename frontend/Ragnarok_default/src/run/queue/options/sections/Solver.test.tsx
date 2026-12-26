/** The Crossover and Fixed limits as bounds controls. Crossover: on unless the project says otherwise, and an edit keeps the other advanced settings. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import type { AdvancedSolveOptions } from 'app/project_settings/logic/advancedSolve';
import { SolverSection } from './Solver';
import { click, mount, type Mounted } from 'app/testing/dom';

const noop = () => undefined;
let mounted: Mounted | null = null;
const realFetch = global.fetch;
beforeEach(() => { global.fetch = jest.fn(async () => ({ ok: false })) as unknown as typeof fetch; });
afterEach(async () => { await mounted?.unmount(); mounted = null; global.fetch = realFetch; });

const section = (
  advancedSolve: AdvancedSolveOptions | undefined, onChange: (v: AdvancedSolveOptions) => void,
  backend = 'pypsa', onBackendChange: (v: string) => void = noop,
) => (
  <SolverSection
    backend={backend} onBackendChange={onBackendChange}
    solverThreads={0} solverType="hipo" solveAcceptance="lenient" objectiveAutoScale queuePollSeconds={2}
    advancedSolve={advancedSolve} onAdvancedSolveChange={onChange} onSolverThreadsChange={noop} onSolverTypeChange={noop}
    onSolveAcceptanceChange={noop} onObjectiveAutoScaleChange={noop} onQueuePollSecondsChange={noop}
  />
);
const buttons = (group = 'Crossover') => Array.from(mounted!.container.querySelectorAll<HTMLButtonElement>(`[aria-label="${group}"] button`));
const pressed = (group?: string) => buttons(group).filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent);

describe('SolverSection crossover', () => {
  it('shows On when unset and stores Off beside the other advanced settings', async () => {
    const onChange = jest.fn<(v: AdvancedSolveOptions) => void>();
    mounted = await mount(section({ solverName: 'tz-highs' }, onChange));
    expect(pressed()).toEqual(['On']);
    await click(buttons()[1]);
    expect(onChange).toHaveBeenLastCalledWith({ solverName: 'tz-highs', crossover: 'off' });
  });
  it('shows the stored value', async () => {
    mounted = await mount(section({ crossover: 'auto' }, noop));
    expect(pressed()).toEqual(['Auto']);
  });
});

describe('SolverSection fixed limits as bounds', () => {
  const GROUP = 'Fixed limits as bounds';
  it('is off when unset and stores On beside the other advanced settings', async () => {
    const onChange = jest.fn<(v: AdvancedSolveOptions) => void>();
    mounted = await mount(section({ crossover: 'off' }, onChange));
    expect(pressed(GROUP)).toEqual(['Off']);
    await click(buttons(GROUP)[1]);
    expect(onChange).toHaveBeenLastCalledWith({ crossover: 'off', fixedLimitsAsBounds: true });
  });
  it('shows the stored value', async () => {
    mounted = await mount(section({ fixedLimitsAsBounds: true }, noop));
    expect(pressed(GROUP)).toEqual(['On']);
  });
});

describe('SolverSection engine of an old project', () => {
  const usePypsa = () => Array.from(mounted!.container.querySelectorAll('button')).find((b) => b.textContent === 'Use PyPSA');
  it('says nothing about the engine of a PyPSA project', async () => {
    mounted = await mount(section(undefined, noop));
    expect(usePypsa()).toBeUndefined();
  });
  it('names an engine that is gone and changes it only on a click', async () => {
    const onBackendChange = jest.fn<(v: string) => void>();
    mounted = await mount(section(undefined, noop, 'mago', onBackendChange));
    expect(mounted.container.textContent).toContain('"mago"');
    expect(onBackendChange).not.toHaveBeenCalled();
    await click(usePypsa()!);
    expect(onBackendChange).toHaveBeenCalledWith('pypsa');
  });
});
