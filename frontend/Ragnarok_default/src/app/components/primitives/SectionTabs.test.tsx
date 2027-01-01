/** SectionTabs: one group at a time, the open one remembered, drafts kept, and nothing missing or wrong hidden without a mark. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from '@jest/globals';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { click, mount, setValue, type Mounted } from 'app/testing/dom';
import { revealSectionTab, SectionTab, SectionTabs } from './SectionTabs';

const KEY = 'ui:section-tab:item';
let mounted: Mounted | null = null;
beforeEach(() => window.localStorage.clear());
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const show = async (children: React.ReactNode) => {
  mounted = await mount(<SectionTabs id="item" label="Item">{children}</SectionTabs>);
  return mounted.container;
};
const tab = (root: HTMLElement, label: string) => Array.from(root.querySelectorAll<HTMLButtonElement>('.section-tabs button')).find((b) => b.textContent?.startsWith(label))!;
const open = (root: HTMLElement) => Array.from(root.querySelectorAll<HTMLElement>('[data-section-tab]:not([hidden])')).map((p) => p.dataset.sectionTab);
const mark = (root: HTMLElement, label: string) => tab(root, label).querySelector('[role="img"]')?.getAttribute('aria-label') ?? null;
const two = [<SectionTab key="a" id="a" label="First">one</SectionTab>, <SectionTab key="b" id="b" label="Second">two</SectionTab>];

describe('SectionTabs', () => {
  it('opens the first group, then the one that was open last', async () => {
    let root = await show(two);
    expect(open(root)).toEqual(['item.a']);
    await click(tab(root, 'Second'));
    expect(open(root)).toEqual(['item.b']);
    await mounted!.unmount();
    root = await show(two);
    expect(open(root)).toEqual(['item.b']);
  });

  it('opens the first group for a saved id that is not there', async () => {
    window.localStorage.setItem(KEY, JSON.stringify('gone'));
    expect(open(await show(two))).toEqual(['item.a']);
  });

  it('draws no strip for one group', async () => {
    const root = await show([two[0], false]);
    expect(root.querySelector('.section-tabs')).toBeNull();
    expect(root.textContent).toBe('one');
  });

  it('keeps what is typed and not stored when another group is opened', async () => {
    const root = await show([<SectionTab key="a" id="a" label="First"><NumberDraftInput aria-label="n" value={1} onCommit={() => undefined} /></SectionTab>, two[1]]);
    const field = root.querySelector<HTMLInputElement>('[aria-label="n"]')!;
    await setValue(field, '12');
    await click(tab(root, 'Second'));
    await click(tab(root, 'First'));
    expect(root.querySelector<HTMLInputElement>('[aria-label="n"]')!.value).toBe('12');
  });

  it('marks a closed group with an empty needed input, and drops the mark when it is filled', async () => {
    function Needed() {
      const [v, setV] = React.useState('');
      return <input aria-label="n" placeholder="needed" value={v} onChange={(e) => setV(e.target.value)} />;
    }
    const root = await show([two[0], <SectionTab key="b" id="b" label="Second"><Needed /></SectionTab>]);
    expect(mark(root, 'First')).toBeNull();
    expect(mark(root, 'Second')).toContain('needed');
    await setValue(root.querySelector<HTMLInputElement>('[aria-label="n"]'), '3');
    await click(tab(root, 'First'));
    expect(mark(root, 'Second')).toBeNull();
  });

  it('marks a message as an error and a stated problem as a warning, with their words', async () => {
    const root = await show([
      two[0],
      <SectionTab key="b" id="b" label="Second"><p role="alert">Minimum above maximum.</p></SectionTab>,
      <SectionTab key="c" id="c" label="Third" problem="No cost is stated.">three</SectionTab>,
    ]);
    expect(mark(root, 'Second')).toBe('Minimum above maximum.');
    expect(tab(root, 'Second').className).toContain('subnav-btn--error');
    expect(mark(root, 'Third')).toBe('No cost is stated.');
    expect(tab(root, 'Third').className).toContain('subnav-btn--warn');
  });

  it('opens the group an element is in, also through a strip inside it', async () => {
    const root = await show([two[0], (
      <SectionTab key="b" id="b" label="Second">
        <SectionTabs id="inner" label="Inner"><SectionTab id="x" label="X">x</SectionTab><SectionTab id="y" label="Y"><i id="target">y</i></SectionTab></SectionTabs>
      </SectionTab>
    )]);
    await React.act(async () => { revealSectionTab(root.querySelector('#target')!); });
    expect(open(root)).toEqual(['item.b', 'inner.y']);
  });
});
