import { beforeEach, expect, jest, test } from '@jest/globals';
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { WorkbookModel } from 'lib/types';
import { ToastProvider } from 'shared/components/Toast';
import * as api from './api';
import { SitingView } from './SitingView';

jest.mock('./api');
jest.mock('./SitingMap', () => ({ SitingMap: () => null }));
jest.mock('./PlanFields', () => ({ PlanFields: () => null }));
jest.mock('./PreviewTables', () => ({ PreviewTables: () => null }));

const applied = { application: 'a1', potential: 'p1', name: 'sites', mw: 10, pieces: 1, way: 'existing' };
const asModel = (n: number) => ({ buses: [{ name: `b${n}` }], generators: [] } as unknown as WorkbookModel);

beforeEach(() => {
  window.localStorage.setItem('ui:siting:potential', JSON.stringify('p1'));
  jest.mocked(api.listPotentials).mockResolvedValue({ potentials: [{ id: 'p1', name: 'sites' }], applied: [applied] } as never);
  jest.mocked(api.getPotential).mockResolvedValue({ id: 'p1', name: 'sites', plan: { mapping: { layer: '', crs: '' } }, layers: [] } as never);
  jest.mocked(api.previewPlan).mockResolvedValue({ carriers: [], totals: undefined, missing: [], notes: [], applied: [] } as never);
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
  render(<App />);
  await waitFor(() => expect(api.previewPlan).toHaveBeenCalledTimes(1));
  expect(sync).toHaveBeenCalledTimes(1);

  await act(async () => { fireEvent.click(await screen.findByText('Take out')); });
  await waitFor(() => expect(api.previewPlan).toHaveBeenCalledTimes(2));
  // Once at the opening and once before the plants were taken out, not after.
  expect(sync).toHaveBeenCalledTimes(2);
  expect(screen.getByText('Undo the last change')).toBeTruthy();

  // An edit of the user still goes to the server.
  await act(async () => { fireEvent.click(screen.getByText('edit')); });
  await waitFor(() => expect(sync).toHaveBeenCalledTimes(3));
});
