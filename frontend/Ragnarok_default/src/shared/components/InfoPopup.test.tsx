/** InfoPopup: opens by pointer, focus and tap; its link can be reached; Escape, leaving and a press elsewhere close it. */
import React, { act } from 'react';
import { afterEach, beforeEach, expect, it, jest } from '@jest/globals';
import { click, mount, type Mounted } from 'shared/testing/dom';
import { InfoPopup } from './InfoPopup';

let mounted: Mounted;
beforeEach(async () => {
  jest.useFakeTimers();
  mounted = await mount(<><InfoPopup title="the spread">What it is <a href="https://example.org/">Source</a></InfoPopup><button>Other</button></>);
});
afterEach(async () => { await mounted.unmount(); jest.useRealTimers(); });

const mark = () => mounted.container.querySelector<HTMLButtonElement>('button[aria-label="About the spread"]')!;
const box = () => mounted.container.querySelector('[role="group"]');
const link = () => mounted.container.querySelector('a')!;
const fire = (node: EventTarget, event: Event) => act(async () => { node.dispatchEvent(event); });
const over = async (from: Element, to: Element) => {
  await fire(from, new MouseEvent('mouseout', { bubbles: true, relatedTarget: to }));
  await fire(to, new MouseEvent('mouseover', { bubbles: true, relatedTarget: from }));
};
const wait = () => act(async () => { jest.advanceTimersByTime(1000); });
const escape = () => fire(document.activeElement ?? document.body, new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

it('opens under the pointer and stays while the pointer goes to the link', async () => {
  expect(box()).toBeNull();
  expect(mark().getAttribute('aria-expanded')).toBe('false');
  await over(document.body, mark());
  expect(box()?.textContent).toBe('What it is Source');
  await over(mark(), document.body);
  await over(document.body, link());
  await wait();
  expect(box()).not.toBeNull();
  await over(link(), document.body);
  await wait();
  expect(box()).toBeNull();
});

it('opens by focus, keeps open on its link, and gives the focus back at Escape', async () => {
  await act(async () => mark().focus());
  await act(async () => link().focus());
  expect(box()).not.toBeNull();
  await escape();
  expect(box()).toBeNull();
  expect(document.activeElement).toBe(mark());
  await click(mark());
  await act(async () => mounted.container.querySelector<HTMLButtonElement>('button:not([aria-label])')!.focus());
  expect(box()).toBeNull();
});

it('opens by a tap and closes with a press elsewhere', async () => {
  await click(mark());
  expect(box()).not.toBeNull();
  await fire(link(), new Event('pointerdown', { bubbles: true }));
  expect(box()).not.toBeNull();
  await fire(document.body, new Event('pointerdown', { bubbles: true }));
  expect(box()).toBeNull();
});

it('closes at Escape when only the pointer opened it', async () => {
  await over(document.body, mark());
  await escape();
  expect(box()).toBeNull();
});
