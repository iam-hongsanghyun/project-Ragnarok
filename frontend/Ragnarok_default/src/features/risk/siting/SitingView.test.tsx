import { beforeEach, expect, jest, test } from '@jest/globals';
import React, { act } from 'react';
import type { WorkbookModel } from 'lib/types';
import { ToastProvider } from 'shared/components/Toast';
import { mount } from 'shared/testing/dom';
import * as api from './api';
import { SitingView } from './SitingView';

jest.mock('./api');
jest.mock('./SitingMap', () => ({ SitingMap: () => null }));
jest.mock('./screening/ScreeningPane', () => ({ ScreeningPane: ({ onPotential }: { onPotential: (id: string) => void }) => <button onClick={() => onPotential('p1')}>hand over</button> }));
jest.mock('./PlanFields', () => ({ PlanFields: () => null }));
jest.mock('./PreviewTables', () => ({ PreviewTables: () => null }));

const applied = { application: 'a1', potential: 'p1', name: 'sites', mw: 10, pieces: 1, way: 'existing' };
const asModel = (n: number) => ({ buses: [{ name: `b${n}` }], generators: [] } as unknown as WorkbookModel);

beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('ui:siting:potential', JSON.stringify('p1'));
  jest.mocked(api.listPotentials).mockResolvedValue({ potentials: [{ id: 'p1', name: 'sites' }], applied: [applied] } as never);
  jest.mocked(api.getPotential).mockResolvedValue({ id: 'p1', name: 'sites', kind: 'points', filename: 'sites.csv', rows: 0, columns: [], sample: [], plan: { mapping: { layer: '', crs: '' } }, layers: [] } as never);
  jest.mocked(api.previewPlan).mockResolvedValue({ carriers: [], totals: undefined, missing: [], blocked: [], notes: [] } as never);
  jest.mocked(api.removeApplied).mockResolvedValue({ removed: 1, journalEntry: 7 } as never);
});

test('a model that comes back from the server is not saved again, so the last change can be undone', async () => {
  const sync = jest.fn(async () => undefined);
  function App() {
    const [n, setN] = React.useState(0);
    const model = React.useMemo(() => asModel(n), [n]);
    return (
      <ToastProvider>
        <button onClick={() => setN(9)}>edit</button>
        <SitingView model={model} bounds={null} onSyncModel={sync} onModelChanged={async () => setN(1)} expansionResults={null} currencySymbol="$" />
      </ToastProvider>
    );
  }
  const { container, unmount } = await mount(<App />);
  const settle = () => act(async () => { await new Promise((r) => { setTimeout(r, 600); }); });
  const press = async (text: string) => {
    const button = Array.from(container.querySelectorAll('button')).find((b) => b.textContent === text);
    await act(async () => { button!.click(); });
    await settle();
  };
  await settle();
  expect(sync).toHaveBeenCalledTimes(1);

  // Once before the plants are taken out, and not after.
  await press('Take out');
  expect(sync).toHaveBeenCalledTimes(2);
  expect(container.textContent).toContain('Undo the last change');

  // An edit of the user still goes to the server.
  await press('edit');
  expect(sync).toHaveBeenCalledTimes(3);
  await unmount();
});

test('screening is a part of Siting, and the sites it hands over open as a potential', async () => {
  window.localStorage.removeItem('ui:siting:potential');
  window.localStorage.setItem('ui:siting:view', JSON.stringify('screening'));
  const { container, unmount } = await mount(
    <ToastProvider><SitingView model={asModel(0)} bounds={null} onSyncModel={async () => undefined} onModelChanged={async () => undefined} expansionResults={null} currencySymbol="$" /></ToastProvider>,
  );
  const button = () => Array.from(container.querySelectorAll('button')).find((b) => b.textContent === 'hand over');
  expect(button()).toBeDefined();
  await act(async () => { button()!.click(); });
  expect(button()).toBeUndefined();
  expect(window.localStorage.getItem('ui:siting:potential')).toBe('"p1"');
  await unmount();
});
