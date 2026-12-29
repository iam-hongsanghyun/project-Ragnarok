/**
 * CompositeForm with a mocked backend: the types load, Connections come first and are populated from the model, a chosen port
 * reaches the preview request, the preview says what will be created and draws the schematic, and Add hands the change set to onApply.
 */
import React from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';
import type { WorkbookModel } from 'app/types';
import type { PlantChange } from 'app/composites/logic/plants';
import { fetchPlantTypes, loadTechnologyValues, previewPlant, type PlantField, type PlantType } from 'app/composites/api';
import { CompositeForm, specFromValues } from './CompositeForm';
import { button, click, mount, settle, type Mounted } from 'app/testing/dom';

jest.mock('app/composites/api');
jest.mock('component/demand/p2x/api');
const mockTypes = jest.mocked(fetchPlantTypes);
const mockPreview = jest.mocked(previewPlant);
const mockLoad = jest.mocked(loadTechnologyValues);

const fields: PlantField[] = [
  { key: 'plantId', label: 'Plant name', kind: 'text', default: '', advanced: false },
  { key: 'bus', label: 'Electricity bus (power out)', kind: 'bus', default: null, advanced: false, port: 'electricity', blank: 'first electricity bus', help: 'Where power is delivered.' },
  { key: 'gasBus', label: 'Gas bus (fuel in)', kind: 'bus', default: null, advanced: false, port: 'gas', blank: 'create one with a supplier', help: 'Where gas comes from.' },
  { key: 'designatedGenerators', label: 'Matched generators', kind: 'generators', default: [], advanced: false, port: 'generators', blank: 'none' },
  { key: 'extendable', label: 'Let the solver size it', kind: 'bool', default: false, advanced: false },
  { key: 'pNom', label: 'Capacity', kind: 'number', default: 200, advanced: false, unit: 'MW' },
  { key: 'gasPrice', label: 'Gas price', kind: 'number', default: null, advanced: true },
  { key: 'params', label: 'Parameter overrides', kind: 'json', default: {}, advanced: true },
];

const valueField: PlantField = {
  key: 'params', label: 'Technology values', kind: 'params', default: {}, advanced: false,
  entries: [
    { key: 'ccgt.capex', technology: 'ccgt', label: 'Overnight cost', unit: 'currency/kW', blank: 'must be stated when the solver sizes it', when: { turbine: ['ccgt'] } },
    { key: 'ocgt.capex', technology: 'ocgt', label: 'Overnight cost', unit: 'currency/kW', blank: 'must be stated when the solver sizes it', when: { turbine: ['ocgt'] } },
  ],
};

describe('specFromValues', () => {
  it('sends stated technology values as numbers, an emptied one as null, and an open choice not at all', () => {
    const cyclic: PlantField = { key: 'cyclicSoc', label: 'Cyclic', kind: 'bool', default: null, advanced: false };
    expect(specFromValues([valueField, cyclic], { params: { 'ccgt.capex': '900', 'ocgt.capex': '' }, cyclicSoc: '' })).toEqual({ error: null, spec: { params: { 'ccgt.capex': 900, 'ocgt.capex': null } } });
    expect(specFromValues([cyclic], { cyclicSoc: false }).spec).toEqual({ cyclicSoc: false });
  });
  it('omits blanks (not stated), parses numbers and JSON, keeps booleans and chosen generators', () => {
    const { spec, error } = specFromValues(fields, { plantId: '', bus: 'grid', gasBus: '', designatedGenerators: ['solar'], extendable: false, pNom: '400', gasPrice: '', params: '{"ccgt.min_load": 0.35}' });
    expect(error).toBeNull();
    expect(spec).toEqual({ bus: 'grid', designatedGenerators: ['solar'], extendable: false, pNom: 400, params: { 'ccgt.min_load': 0.35 } });
  });
  it('reports a non-numeric number and invalid JSON instead of sending them', () => {
    expect(specFromValues(fields, { pNom: 'abc' }).error).toMatch(/Capacity must be a number/);
    expect(specFromValues(fields, { pNom: '1', params: '{oops' }).error).toMatch(/not valid JSON/);
  });
  it('an empty JSON object and an empty generator list are no override', () => {
    expect(specFromValues(fields, { pNom: '1', params: '{}', designatedGenerators: [] }).spec).toEqual({ extendable: false, pNom: 1 });
  });
});

const types: PlantType[] = [{ id: 'ccgt', label: 'CCGT (gas turbine)', description: 'Combined-cycle gas plant.', defaults: {}, fields }];
const change = { remove: {}, release: [], kept: { buses: [], carriers: [] }, fragment: { sheets: { links: [{ name: 'ccgt', bus0: 'ng', bus1: 'KR-1', efficiency: 0.58 }] } } } as unknown as PlantChange;
const model = { buses: [{ name: 'KR-1', carrier: 'AC' }, { name: 'ng', carrier: 'gas' }], generators: [{ name: 'solar', carrier: 'solar', bus: 'KR-1' }] } as unknown as WorkbookModel;

let mounted: Mounted | null = null;
beforeEach(() => { jest.useFakeTimers(); });
afterEach(async () => { await mounted?.unmount(); mounted = null; jest.useRealTimers(); jest.resetAllMocks(); });

describe('CompositeForm', () => {
  it('shows Connections first, previews with the chosen ports, draws the schematic and applies', async () => {
    mockTypes.mockResolvedValue(types);
    mockPreview.mockResolvedValue({ plantId: 'ccgt', type: 'ccgt', label: 'CCGT ccgt', summary: [], warnings: ['Check the gas price.'], rowCounts: { links: 1, RAGNAROK_PLANTS: 1 }, spec: {}, change } as never);
    const onApply = jest.fn<(change: PlantChange, id: string) => void>();
    mounted = await mount(<CompositeForm model={model} onApply={onApply} />);
    await settle();
    await act(async () => { jest.advanceTimersByTime(300); });
    await settle();
    const root = mounted.container;
    const text = root.textContent ?? '';
    expect(text.indexOf('Connections')).toBeGreaterThan(-1);
    expect(text.indexOf('Connections')).toBeLessThan(text.indexOf('Size and parameters'));
    expect(text).toContain('Where gas comes from.');
    expect(text).toContain('(create one with a supplier)');
    const gas = root.querySelector('#cmp-gasBus') as HTMLSelectElement;
    expect(Array.from(gas.options).map((o) => o.value)).toEqual(['', 'ng']);               // only gas buses for the gas port
    expect(Array.from((root.querySelector('#cmp-bus') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', 'KR-1']);
    expect(text).toContain('Not classified');                                        // solar has no carrier classification row: listed under Not classified
    expect(text).toContain('Creates: 1 links.');
    expect(text).toContain('electricity out to bus');
    expect(text).toContain('gas in from bus');
    expect(root.querySelector('[data-testid="connection-schematic"] svg')).not.toBeNull();
    expect(text).toContain('Check the gas price.');
    await click(button(root, 'Add CCGT'));
    expect(onApply).toHaveBeenCalledWith(change, 'Added CCGT ccgt');
  });

  it('fills in nothing by itself and writes the technology data into the fields when asked', async () => {
    const turbine: PlantField = { key: 'turbine', label: 'Turbine', kind: 'select', default: null, advanced: false, options: ['ccgt', 'ocgt'] };
    mockTypes.mockResolvedValue([{ ...types[0], loadable: true, fields: [turbine, { ...fields[6], advanced: false }, valueField] }]);
    mockPreview.mockRejectedValue(new Error('State the gas price (gasPrice).'));
    mockLoad.mockResolvedValue({ gasPrice: 35, params: { 'ccgt.capex': 900 } });
    mounted = await mount(<CompositeForm model={model} onApply={jest.fn<() => void>()} />);
    await settle();
    const root = mounted.container;
    const price = root.querySelector('#cmp-gasPrice') as HTMLInputElement;
    expect([price.value, (root.querySelector('#cmp-turbine') as HTMLSelectElement).value]).toEqual(['', '']);
    expect(mockLoad).not.toHaveBeenCalled();
    expect(root.querySelector('#cmp-param-ccgt\\.capex')).toBeNull();                          // no turbine chosen yet
    await act(async () => { const s = root.querySelector('#cmp-turbine') as HTMLSelectElement; s.value = 'ccgt'; s.dispatchEvent(new Event('change', { bubbles: true })); });
    await click(button(root, 'Load technology data'));
    await settle();
    expect(mockLoad).toHaveBeenCalledWith('ccgt', { turbine: 'ccgt' }, null);
    expect(price.value).toBe('35');
    expect((root.querySelector('#cmp-param-ccgt\\.capex') as HTMLInputElement).value).toBe('900');
    expect(root.textContent).toContain('2 values loaded');
    expect(root.textContent).not.toContain('Verified');
    await act(async () => { jest.advanceTimersByTime(300); });
    await settle();
    expect(root.textContent).toContain('State the gas price (gasPrice).');
  });

  it('says so when the types cannot be loaded', async () => {
    mockTypes.mockRejectedValue(new Error('backend down'));
    mounted = await mount(<CompositeForm model={model} onApply={jest.fn<() => void>()} />);
    await settle();
    expect(mounted.container.textContent).toContain('backend down');
  });
});
