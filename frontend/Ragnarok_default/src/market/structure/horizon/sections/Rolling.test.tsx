import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import type { PathwayConfig, RollingHorizonConfig, WorkbookModel } from 'app/types';
import { RollingSection } from './Rolling';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const pathway = { enabled: false, planningMode: 'single_period', periods: [] } as unknown as PathwayConfig;
const model = { snapshots: [] } as unknown as WorkbookModel;
let box: HTMLDivElement;
let root: Root;

beforeEach(() => { box = document.body.appendChild(document.createElement('div')); root = createRoot(box); });
afterEach(() => { act(() => root.unmount()); box.remove(); });

/** 100 h in windows of 24 h that overlap by 12 h. */
function open() {
  const changed = jest.fn<(config: RollingHorizonConfig) => void>();
  act(() => root.render(<RollingSection
    rollingConfig={{ enabled: true, horizonSnapshots: 24, overlapSnapshots: 12, stepSnapshots: 12 }} onRollingConfigChange={changed}
    pathwayConfig={pathway} maxSnapshots={100} snapshotStart={0} snapshotEnd={100} snapshotWeight={1} model={model} />));
  const type = (id: string, value: string) => {
    const input = box.querySelector<HTMLInputElement>(`#${id}`)!;
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    act(() => { input.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); });
  };
  return { changed, type };
}

test('the stated window length is stored, also where it does not divide the run', () => {
  const { changed, type } = open();
  type('rs-rolling-length', '36');
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ horizonSnapshots: 36, horizonHours: 36, overlapSnapshots: 12, overlapHours: 12 }));
});

test('one window is possible, and an overlap that is cut is said', () => {
  const { changed, type } = open();
  type('rs-rolling-chunks', '1');
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ horizonSnapshots: 100 }));
  expect(box.querySelector('[role=status]')).toBeNull();
  type('rs-rolling-overlap', '30');
  expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ horizonSnapshots: 24, overlapSnapshots: 23 }));
  expect(box.querySelector('[role=status]')?.textContent).toContain('The overlap was cut');
});
