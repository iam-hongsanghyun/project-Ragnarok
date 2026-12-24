/** The menus of the top bar: opening, moving, choosing, keys, badges, jumps, and pointing at a view for the tour. */
import React, { act, useMemo, useState } from 'react';
import { afterEach, describe, expect, it } from '@jest/globals';
import type { WorkspaceTab } from 'lib/types';
import { click, mount, settle, type Mounted } from 'shared/testing/dom';
import { AreaMenus, FileMenu, SingleViews, type ValidationResult } from './MenuBar';
import { findTarget, usePointAtView } from './pointedView';
import { groupViews } from './tabs/areas';
import type { ExternalTabModule } from './tabs/external/types';
import { viewsOnOffer } from './tabs/viewsOnOffer';

let contentDraws = 0;
function Content({ tab, setTab }: { tab: WorkspaceTab; setTab: (t: WorkspaceTab) => void }) {
  contentDraws += 1;
  return <main><output>{tab}</output><button id="jump" type="button" onClick={() => setTab('Siting')}>jump</button></main>;
}
function Pointer({ at }: { at: string }) { usePointAtView(`[data-tour="${at}"]`); return null; }

const NONE: ExternalTabModule[] = [];
interface Props { external?: ExternalTabModule[]; start?: WorkspaceTab; validation?: ValidationResult | null; point?: string }
function Harness({ external = NONE, start = 'Welcome', validation = null, point }: Props) {
  const [tab, setTab] = useState<WorkspaceTab>(start);
  const { areas, single } = useMemo(() => groupViews(viewsOnOffer(external)), [external]);
  const shared = { tab, onTabChange: setTab, validateResult: validation, pluginCount: 2 };
  return (
    <>
      <AreaMenus areas={areas} {...shared} />
      <SingleViews views={single} {...shared} />
      <Content tab={tab} setTab={setTab} />
      {point && <Pointer at={point} />}
    </>
  );
}

let m: Mounted | null = null;
const show = async (props: Props = {}) => { m = await mount(<Harness {...props} />); await settle(); };
afterEach(async () => { await m?.unmount(); m = null; });

const q = (s: string) => document.querySelector<HTMLElement>(s);
const area = (id: string) => q(`[data-tour="area-${id}"]`);
const view = (id: string) => q(`[role="menu"] [data-tour="nav-${id}"]`);
const openMenu = () => q('[role="menu"]')?.getAttribute('aria-label') ?? null;
const tab = () => q('output')?.textContent;
const send = async (node: Element, event: Event) => { await act(async () => { node.dispatchEvent(event); }); await settle(); };
const key = (k: string) => send(document.activeElement ?? document.body, new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
// React derives pointerenter from pointerover; jsdom has no PointerEvent.
const pointer = (type: string, pointerType = 'mouse') =>
  Object.assign(new MouseEvent(type, { bubbles: true, cancelable: true }), { pointerType });
const focus = async (node: HTMLElement | null) => { await act(async () => { node?.focus(); }); };

describe('with the pointer', () => {
  it('shows the areas and the single views by name, all menus closed', async () => {
    await show();
    expect(Array.from(document.querySelectorAll('.nav-entry-name')).map((n) => n.textContent))
      .toEqual(['Model', 'Setup', 'Results', 'Risk & Siting', 'Training', 'Plugins', 'Settings']);
    expect(openMenu()).toBeNull();
  });

  it('opens a menu, opens the chosen view, closes, and names the view beside its area', async () => {
    await show();
    await click(area('model'));
    expect(openMenu()).toBe('Model');
    expect(area('model')?.getAttribute('aria-expanded')).toBe('true');
    expect(view('forge')?.textContent).toContain('Shape & transform data');
    await click(view('forge'));
    expect(tab()).toBe('Forge');
    expect(openMenu()).toBeNull();
    expect(area('model')?.textContent).toBe('Model: Forge');
    await click(area('model'));
    expect(q('[role="menu"] [aria-current="page"]')).toBe(view('forge'));
  });

  it('closes on a second click and on a press outside', async () => {
    await show();
    await click(area('results'));
    await click(area('results'));
    expect(openMenu()).toBeNull();
    await click(area('results'));
    await send(q('main')!, pointer('pointerdown'));
    expect(openMenu()).toBeNull();
  });

  it('moves with the mouse only while a menu is open, and not by touch', async () => {
    await show();
    await send(area('setup')!, pointer('pointerover'));
    expect(openMenu()).toBeNull();
    await click(area('model'));
    await send(area('setup')!, pointer('pointerover', 'touch'));
    expect(openMenu()).toBe('Model');
    await send(area('risk')!, pointer('pointerover'));
    expect(openMenu()).toBe('Risk & Siting');
  });

  it('draws the menu outside the bar and does not render the content again', async () => {
    await show();
    const drawn = contentDraws;
    await click(area('model'));
    expect(q('nav [role="menu"]')).toBeNull();
    await click(area('model'));
    expect(contentDraws).toBe(drawn);
  });
});

describe('with the keyboard', () => {
  it('has one tab stop; arrows move along the bar and round its ends', async () => {
    await show();
    expect(document.querySelectorAll('[role="menubar"] [tabindex="0"]').length).toBe(1);
    await focus(area('model'));
    await key('ArrowRight');
    expect(document.activeElement).toBe(area('setup'));
    await key('Home');
    await key('ArrowLeft');
    expect(document.activeElement).toBe(area('risk'));
  });

  it('opens downwards, moves, and returns the focus on Escape', async () => {
    await show();
    await focus(area('model'));
    await key('ArrowDown');
    expect(document.activeElement).toBe(view('data'));
    await key('ArrowDown');
    expect(document.activeElement).toBe(view('build'));
    await key('End');
    expect(document.activeElement).toBe(view('forge'));
    await key('ArrowDown');
    expect(document.activeElement).toBe(view('data'));
    await key('c');
    expect(document.activeElement).toBe(view('composites'));
    let heardOutside = false;
    const listen = () => { heardOutside = true; };
    window.addEventListener('keydown', listen);
    await key('Escape');
    window.removeEventListener('keydown', listen);
    expect(openMenu()).toBeNull();
    expect(document.activeElement).toBe(area('model'));
    expect(heardOutside).toBe(false); // Escape closes the menu, not the tour behind it
  });

  it('left and right in an open menu go to the neighbour menu', async () => {
    await show();
    await focus(area('model'));
    await key('Enter');
    await key('ArrowRight');
    expect(openMenu()).toBe('Setup');
    expect(document.activeElement).toBe(view('market'));
    await key('ArrowLeft');
    expect(document.activeElement).toBe(view('data'));
  });
});

describe('after a menu closed', () => {
  const marked = () => document.querySelectorAll('.is-open, [aria-expanded="true"], [aria-controls]').length;
  it('no area keeps the look of an open one, however the menu was closed', async () => {
    await show({ start: 'Build' });
    await click(area('risk'));
    expect(marked()).toBe(1);
    await key('Escape');
    expect(marked()).toBe(0);
    await click(area('model'));
    await send(area('risk')!, pointer('pointerover'));
    expect(marked()).toBe(1);
    await click(area('risk'));
    expect(marked()).toBe(0);
    await click(area('risk'));
    await send(q('main')!, pointer('pointerdown'));
    expect(marked()).toBe(0);
    await click(area('risk'));
    await act(async () => { window.dispatchEvent(new Event('blur')); }); // a press in the page around an embedded frame
    expect(marked()).toBe(0);
    expect(document.querySelectorAll('[role="menubar"] .is-active').length).toBe(1);
  });
});

describe('the rest of the keys', () => {
  it('opens upwards on the last view, chooses with a click key, and Tab leaves the menu', async () => {
    await show();
    await focus(area('results'));
    await key('ArrowUp');
    expect(document.activeElement).toBe(view('history'));
    await key('ArrowUp');
    expect(document.activeElement).toBe(view('reporting'));
    await key('Tab');
    expect(openMenu()).toBeNull();
    expect(document.activeElement).toBe(area('results'));
    await key(' ');
    expect(document.activeElement).toBe(view('analytics'));
    // Enter on a focused button is a click in the browser; the menu must not swallow the key.
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    await send(view('analytics')!, enter);
    expect(enter.defaultPrevented).toBe(false);
    await click(view('analytics'));
    expect(tab()).toBe('Analytics');
    expect(document.activeElement).toBe(area('results'));
  });
});

describe('what the bar says', () => {
  it('follows a jump from anywhere', async () => {
    await show({ start: 'Build' });
    expect(area('model')?.textContent).toBe('Model: Build');
    await click(q('#jump'));
    expect(area('model')?.textContent).toBe('Model');
    expect(area('risk')?.textContent).toBe('Risk & Siting: Siting');
    expect(area('risk')?.getAttribute('aria-current')).toBe('true');
    await click(q('[data-tour="nav-settings"]'));
    expect(q('[data-tour="nav-settings"]')?.getAttribute('aria-current')).toBe('page');
    expect(q('[role="menubar"] [aria-current]')).toBeNull();
  });

  it('opens the only view of an area without a menu', async () => {
    await show({ external: [{ manifest: { id: 'mine', label: 'Mine' }, files: {}, enabled: true, installedAt: '' }] });
    expect(area('more')?.hasAttribute('aria-haspopup')).toBe(false);
    await click(area('more'));
    expect(tab()).toBe('mine');
    expect(openMenu()).toBeNull();
  });

  it('carries the badges on the area and in the menu', async () => {
    await show({ validation: { valid: false, errors: ['a', 'b'], warnings: ['c'] } });
    expect(area('results')?.querySelector('.nav-badge')?.textContent).toBe('3');
    await click(area('results'));
    expect(view('analytics')?.querySelector('.nav-badge')?.textContent).toBe('3');
    expect(q('[data-tour="nav-plugins"] .nav-badge')?.textContent).toBe('2');
  });
});

describe('pointing at a view', () => {
  it('holds its menu open for the step, against a press on the step card', async () => {
    await show({ point: 'nav-history' });
    expect(openMenu()).toBe('Results');
    expect(findTarget('[data-tour="nav-history"]')).toBe(view('history'));
    await send(q('main')!, pointer('pointerdown'));
    expect(openMenu()).toBe('Results');
    await m!.rerender(<Harness point="nav-build" />);
    expect(openMenu()).toBe('Model');
    await m!.rerender(<Harness />);
    expect(openMenu()).toBeNull();
  });

  it('falls back to the area when the user closed the menu, and to nothing for an unknown view', async () => {
    await show({ point: 'nav-history' });
    await key('Escape');
    expect(findTarget('[data-tour="nav-history"]')).toBe(area('results'));
    expect(findTarget('[data-tour="nav-nothing"]')).toBeNull();
  });
});

it('the file name opens the menu with the clearing entries', async () => {
  const done: string[] = [];
  m = await mount(<FileMenu filename="a.xlsx" entries={['Clear', 'Clear cache'].map((label) => ({ id: label, label, onSelect: () => done.push(label) }))} />);
  await click(q('.topbar-file'));
  const items = Array.from(document.querySelectorAll('[role="menu"] [role="menuitem"]'));
  expect(items.map((i) => i.textContent)).toEqual(['Clear', 'Clear cache']);
  await click(items[1]);
  expect(done).toEqual(['Clear cache']);
  expect(openMenu()).toBeNull();
});
