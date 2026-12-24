/** Standard Constraints leads to the growth limits of the carriers, which the Expansion of each part shows. */
import React from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import { button, click, mount, type Mounted } from 'app/testing/dom';
import { placeOf } from 'app/shell/tabs/registry';
import { StandardConstraintsSection, type ConstraintsSectionProps } from './Constraints';

jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

let view: Mounted;
afterEach(async () => { await view.unmount(); });

it('opens the expansion of each part', async () => {
  const opened: string[] = [];
  const props = { model: { carriers: [{ name: 'gas', max_growth: 5 }], generators: [] }, pathwayConfig: { enabled: false, periods: [] }, constraints: [], onNavigate: (id: string) => opened.push(id) };
  view = await mount(<StandardConstraintsSection {...(props as unknown as ConstraintsSectionProps)} />);
  expect(view.container.querySelector('[aria-label="gas max_growth"]')).toBeNull();
  for (const part of ['Generation', 'Renewables', 'Storage', 'Network']) await click(button(view.container, `Component → ${part} → Expansion`));
  expect(opened.map((id) => placeOf(id)?.fn.id)).toEqual(['generation/expansion', 'renewables/expansion', 'storage/expansion', 'network/expansion']);
});
