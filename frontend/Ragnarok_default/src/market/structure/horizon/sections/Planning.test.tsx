import React from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import type { PathwayConfig } from 'app/types';
import { button, click, mount, setValue, type Mounted } from 'app/testing/dom';
import { PlanningSection } from './Planning';

const off = { enabled: false, planningMode: 'single_period', snapshotMappingMode: 'explicit_period_column', periods: [], selectedPeriod: null } as unknown as PathwayConfig;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; });

it('writes no period of its own and adds the year that is typed', async () => {
  const onChange = jest.fn<(c: PathwayConfig) => void>();
  mounted = await mount(<PlanningSection pathwayConfig={off} onPathwayConfigChange={onChange} />);
  await click(button(mounted.container, 'Pathway'));
  const on = onChange.mock.calls[0][0];
  expect([on.enabled, on.periods]).toEqual([true, []]);
  await mounted.unmount();
  mounted = await mount(<PlanningSection pathwayConfig={on} onPathwayConfigChange={onChange} />);
  expect(button(mounted.container, 'Add period')?.disabled).toBe(true);
  const input = mounted.container.querySelector<HTMLInputElement>('[aria-label="New period"]') as HTMLInputElement;
  await setValue(input, '2035');
  await React.act(async () => { input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); });
  await click(button(mounted.container, 'Add period'));
  expect(onChange.mock.lastCall?.[0].periods).toEqual([{ period: 2035, objectiveWeight: null, yearsWeight: null }]);
});
