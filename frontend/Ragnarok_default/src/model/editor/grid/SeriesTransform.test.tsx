/** A transform of a series writes the log on the server: the browser's model goes there first and comes back after it, or its next push would undo the entry. */
import React from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import { DialogProvider } from 'app/components/Dialog';
import { button, click, mount, settle, stubFetch, type Mounted } from 'app/testing/dom';
import type { WorkbookModel } from 'app/types';
import { SeasonalRatingPanel, type SeasonalRatingOptions } from 'component/network/line_rating/SeasonalRatingPanel';
import { TablesPane } from './TablesPane';

jest.mock('./InputAnalyser', () => ({ InputAnalyser: () => null })); // its charts are ES modules, which jest does not read
jest.mock('./DataGrid', () => ({ DataGrid: () => null })); // it draws on a canvas and measures itself
jest.mock('./ColumnStatsPanel', () => ({ ColumnStatsPanel: () => null }));

const fetchBefore = globalThis.fetch;
let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; globalThis.fetch = fetchBefore; window.localStorage.clear(); });
const nothing = () => {};

it('pushes the model, transforms, and reads the model again', async () => {
  window.localStorage.setItem('ui:tables:series-transform:tx-mode', JSON.stringify('add'));
  const order: string[] = [];
  const page = { name: 'loads-p_set', kind: 'series', total: 1, offset: 0, limit: 1, columns: ['snapshot', 'town'], rows: [{ snapshot: '2030-06-01T00:00:00', town: 90 }] };
  const calls = stubFetch((url) => { if (url.includes('/transform')) order.push('transform'); return { json: page }; });
  mounted = await mount(
    <DialogProvider>
      <TablesPane
        model={{ loads: [{ name: 'town' }] } as unknown as WorkbookModel} sel={{ kind: 'ts', sheet: 'loads-p_set' }} currencySymbol="" editableTs
        onSelChange={nothing} onUpdate={nothing} onAddRow={nothing} onDeleteRow={nothing} onAddColumn={nothing} onDeleteColumn={nothing} onRenameColumn={nothing}
        onClearTable={nothing} onImportTsSheet={nothing}
        onSessionSync={async () => { order.push('push'); }} onSessionReload={async () => { order.push('read'); }}
      />
    </DialogProvider>,
  );
  await settle();
  await settle();
  await click(button(mounted.container, 'Transform'));
  await click(button(mounted.container, 'Apply to all columns'));
  await settle();
  expect(order).toEqual(['push', 'transform', 'read']);
  expect(calls.find((c) => c.url.includes('/transform'))?.body).toMatchObject({ op: 'scale', mode: 'add' });
});

it('sends how a seasonal rating acts on the one before', async () => {
  window.localStorage.setItem('ui:forge:seasonal-rating:rows', JSON.stringify({ wire: { summer: '16', winter: '18' } }));
  window.localStorage.setItem('ui:forge:seasonal-rating:months-text', JSON.stringify('6-8'));
  const sent: SeasonalRatingOptions[] = [];
  mounted = await mount(
    <SeasonalRatingPanel
      model={{ lines: [{ name: 'wire', s_nom: 20 }] } as unknown as WorkbookModel} onStatus={nothing}
      onApplySeasonalRating={async (opts) => { sent.push(opts); return { ...opts, lines: ['wire'], snapshots: 4 }; }}
    />,
  );
  await click(button(mounted.container, 'Apply to 1 line'));
  expect(sent).toMatchObject([{ ratings: { wire: { summer: 16, winter: 18 } }, compose: true, mode: 'replace' }]);
});
