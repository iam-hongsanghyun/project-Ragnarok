/**
 * CompositesView: each part's view shows only the types that part registered, the plants of those types and the rules it brings;
 * without a part every composite is shown, those without a type (imported rows) too.
 */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import type { WorkbookModel } from 'app/types';
import { fetchPlantTypes, type PlantType } from 'app/composites/api';
import { CompositesTabs } from 'component/composites/CompositesTabs';
import { CompositesView } from './CompositesView';
import { COMPOSITES_TABS } from './menuItem';
import { GenerationPlantsView } from 'component/generation/plants/GenerationPlantsView';
import { StoragePlantsView } from 'component/storage/plants/StoragePlantsView';
import { P2XPlantsView } from 'component/demand/p2x/P2XPlantsView';
import { button, click, mount, settle, type Mounted } from 'app/testing/dom';

jest.mock('app/composites/api');
jest.mock('component/demand/p2x/api');
jest.mock('component/demand/p2x/P2XResultsPanel', () => ({ P2XResultsPanel: () => null })); // it draws with echarts, which jest cannot read
jest.mock('component/demand/p2x/RfnboPanel', () => ({ RfnboPanel: () => null }));

const type = (id: string, part: string): PlantType => ({ id, part, label: `Label ${id}`, description: '', fields: [], defaults: {}, technology: null });
const TYPES = [type('ccgt', 'generation'), type('bess', 'storage'), type('p2x', 'demand')];
const plant = (plantId: string, typeId: string) => ({ name: plantId, plant: plantId, json: JSON.stringify({ plantId, type: typeId, label: plantId, bus: 'b', spec: {}, components: [] }) });
const model = {
  buses: [{ name: 'b', carrier: 'AC' }],
  generators: [{ name: 'g', bus: 'b', plant: 'from_file' }],
  RAGNAROK_PLANTS: [plant('gas_1', 'ccgt'), plant('battery_1', 'bess'), plant('fuel_1', 'p2x')],
  RAGNAROK_CompositeTemplates: [{ name: 'gas_template', type: 'ccgt', spec: '{}' }, { name: 'battery_template', type: 'bess', spec: '{}' }],
} as unknown as WorkbookModel;
const host = { currencySymbol: '€', model, discountRate: 0.05, onApplyPlantChange: () => undefined };

let mounted: Mounted | null = null;
beforeEach(() => {
  window.localStorage.clear();
  jest.mocked(fetchPlantTypes).mockImplementation(async (part?: string) => TYPES.filter((t) => !part || t.part === part));
});
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.resetAllMocks(); });

const plants = (el: HTMLElement) => Array.from(el.querySelectorAll('tr[data-plant]')).map((r) => r.getAttribute('data-plant'));

describe('CompositesView', () => {
  const cases: Array<[string, typeof GenerationPlantsView, string, boolean, string[]]> = [
    ['generation', GenerationPlantsView, 'gas_1', true, ['gas_template (template)', 'gas_1 (instance)']],
    ['storage', StoragePlantsView, 'battery_1', false, ['battery_template (template)', 'battery_1 (instance)']],
    ['demand', P2XPlantsView, 'fuel_1', true, ['fuel_1 (instance)']],
  ];
  it.each(cases)('shows the plants, sources and rules of %s', async (part, View, own, hasRules, sources) => {
    mounted = await mount(<View {...host} />);
    await settle();
    const el = mounted.container;
    expect(plants(el)).toEqual([own]);
    expect(el.textContent).toContain('1 composite of this model has no type');
    expect(fetchPlantTypes).toHaveBeenCalledWith(part);
    expect(Array.from(el.querySelectorAll('button')).some((b) => b.textContent === 'Rules')).toBe(hasRules);
    await click(button(el, 'Place on buses'));
    expect(Array.from(el.querySelectorAll('#cmp-source option')).map((o) => o.textContent)).toEqual([...sources]);
  });

  it('names the types to add when a part has no plant yet', async () => {
    mounted = await mount(<StoragePlantsView {...host} model={{ buses: [] } as unknown as WorkbookModel} />);
    await settle();
    expect(mounted.container.textContent).toContain('create one: Label bess.');
  });

  it('shows every composite without a part, and asks for no types to do so', async () => {
    mounted = await mount(<CompositesView {...host} />);
    await settle();
    expect(plants(mounted.container).sort()).toEqual(['battery_1', 'from_file', 'fuel_1', 'gas_1']);
    expect(fetchPlantTypes).not.toHaveBeenCalled();
  });

  it('opens on each of its tabs what the menu names, with the rules that belong there', async () => {
    const shown: Record<string, unknown> = {};
    for (const tab of COMPOSITES_TABS) {
      const view = await mount(<CompositesTabs tab={tab} {...host} />);
      await settle();
      shown[tab] = [plants(view.container).sort(), Array.from(view.container.querySelectorAll('button')).some((b) => b.textContent === 'Rules')];
      await view.unmount();
    }
    expect(shown).toEqual({
      Composites: [['battery_1', 'from_file', 'fuel_1', 'gas_1'], true],
      'generation/plants/composites': [['gas_1'], true],
      'storage/plants/composites': [['battery_1'], false],
      'demand/p2x/composites': [['fuel_1'], true],
    });
    mounted = await mount(<CompositesTabs tab="generation/plants" {...host} />);
    expect(mounted.container.innerHTML).toBe('');
  });

  it('says why when the server refuses the part', async () => {
    jest.mocked(fetchPlantTypes).mockRejectedValue(new Error("Unknown part 'x'."));
    mounted = await mount(<CompositesView {...host} part="x" />);
    await settle();
    expect(mounted.container.querySelector('[role="alert"]')?.textContent).toBe("Unknown part 'x'.");
  });
});
